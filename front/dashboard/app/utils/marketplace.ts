import MarkdownIt, { type Token } from "markdown-it";

const MAX_ENVELOPE = 2 * 1024 * 1024;
const MAX_METADATA = 64 * 1024;
const MAX_MARKDOWN = 32 * 1024;
const MAX_ILLUSTRATION_BYTES = 32 * 1024;
const MAX_ILLUSTRATION = Math.ceil(MAX_ILLUSTRATION_BYTES / 3) * 4;
const MAX_DIMENSION = 768;
const utf8 = new TextEncoder();

type Origin = "official" | "third_party" | "community";
type Icon = "settings" | "document" | "data" | "connection" | "chart";
type State = "available" | "active" | "disabled" | "unapproved";

/** Browser-safe projection of an independently verified PNG. */
export interface MarketplaceIllustration {
  sha256: string;
  alt: string;
  source: string;
  width: number;
  height: number;
}

type InstallationPrimitive = string | number | boolean;

/** Non-secret values keyed by installation input ID. */
export type InstallationParameters = Record<string, InstallationPrimitive>;

interface InstallationField {
  id: string;
  label: string;
  required: boolean;
}

export type InstallationInput = InstallationField &
  (
    | { type: "integer"; min: number; max: number }
    | { type: "select"; options: string[] }
    | { type: "boolean" }
    | { type: "text" }
  );

interface InstallationDependency {
  capabilityId: string;
  version: string;
}

export interface MarketplaceInstallation {
  version: 1;
  inputs: InstallationInput[];
  dependencies: InstallationDependency[];
  outputs: string[];
}

/** Bounded, read-only catalogue metadata from the operator approval. */
export interface MarketplaceMetadata {
  name: string;
  description: string;
  publisher: string;
  origin: Origin;
  icon?: Icon;
  category?: string;
  compatibility?: string;
  license?: string;
  features?: string[];
  requirements?: string[];
  permissions?: string[];
  dataCategories?: string[];
  destinations?: string[];
  readme?: string;
  changelog?: string[];
  configurationRequired?: boolean;
  illustrations?: MarketplaceIllustration[];
  installation?: MarketplaceInstallation;
}

export interface MarketplaceRelease {
  capabilityId: string;
  version: string;
  revision?: string;
  installationId?: string;
  installationVersion?: string;
  state: State;
  canManage: boolean;
  releaseSha256?: string;
  parameters?: InstallationParameters;
  marketplace: MarketplaceMetadata;
}

const object = (value: unknown): value is Record<string, unknown> =>
  value !== null &&
  typeof value === "object" &&
  Object.getPrototypeOf(value) === Object.prototype;

const keys = (
  value: Record<string, unknown>,
  allowed: readonly string[],
): boolean => Object.keys(value).every((key) => allowed.includes(key));

const safeText = (value: unknown, limit: number): value is string =>
  typeof value === "string" &&
  value.length > 0 &&
  value.length <= limit &&
  utf8.encode(value).byteLength <= limit &&
  value.trim().length > 0 &&
  !Array.from(value).some((char) => {
    const code = char.charCodeAt(0);
    return (
      code < 32 ||
      (code >= 127 && code <= 159) ||
      /[\u200e\u200f\u202a-\u202e\u2066-\u2069]/u.test(char)
    );
  });

const markdownText = (value: unknown): value is string =>
  typeof value === "string" &&
  value.length <= MAX_MARKDOWN &&
  (value === "" || safeText(value.replaceAll(/\r?\n|\t/g, " "), MAX_MARKDOWN));

const digestPattern = /^[a-f0-9]{64}$/;
const binaryPng = "\x89PNG\r\n\x1a\n";

const parseIllustration = async (
  value: unknown,
): Promise<MarketplaceIllustration | undefined> => {
  if (
    !object(value) ||
    !keys(value, ["sha256", "alt", "png"]) ||
    typeof value.sha256 !== "string" ||
    !digestPattern.test(value.sha256) ||
    !safeText(value.alt, 128) ||
    typeof value.png !== "string" ||
    value.png.length > MAX_ILLUSTRATION ||
    value.png.length % 4 !== 0 ||
    !/^[a-zA-Z0-9+/]+={0,2}$/.test(value.png)
  )
    return undefined;
  try {
    const binary = atob(value.png);
    if (
      binary.length > MAX_ILLUSTRATION_BYTES ||
      !binary.startsWith(binaryPng) ||
      btoa(binary) !== value.png
    )
      return undefined;
    const bytes = Uint8Array.from(binary, (char) => char.charCodeAt(0));
    if (bytes.length < 45 || binary.slice(12, 16) !== "IHDR") return undefined;
    const header = new DataView(bytes.buffer);
    const width = header.getUint32(16);
    const height = header.getUint32(20);
    if (
      header.getUint32(8) !== 13 ||
      width < 1 ||
      height < 1 ||
      width > MAX_DIMENSION ||
      height > MAX_DIMENSION
    )
      return undefined;
    let offset = 33;
    let imageData = false;
    let ended = false;
    while (offset + 12 <= bytes.length) {
      const length = header.getUint32(offset);
      const kind = binary.slice(offset + 4, offset + 8);
      offset += 12 + length;
      if (
        offset > bytes.length ||
        !/^[A-Za-z]{4}$/.test(kind) ||
        ["IHDR", "acTL", "fcTL", "fdAT"].includes(kind)
      )
        return undefined;
      if (kind === "IDAT") imageData = true;
      if (kind === "IEND") {
        ended = length === 0 && offset === bytes.length;
        break;
      }
    }
    if (!imageData || !ended || !globalThis.crypto?.subtle) return undefined;
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
    const actual = Array.from(digest, (byte) =>
      byte.toString(16).padStart(2, "0"),
    ).join("");
    if (actual !== value.sha256) return undefined;
    return {
      sha256: value.sha256,
      alt: value.alt,
      source: `data:image/png;base64,${value.png}`,
      width,
      height,
    };
  } catch {
    return undefined;
  }
};

const textProperties = ["category", "compatibility", "license"] as const;
const listProperties = [
  "features",
  "requirements",
  "permissions",
  "dataCategories",
  "destinations",
  "changelog",
] as const;

const textList = (value: unknown): value is string[] =>
  Array.isArray(value) &&
  value.length <= 32 &&
  value.every((item: unknown) => safeText(item, 512));

const capabilityIdentifier = (value: unknown): value is string =>
  typeof value === "string" &&
  value.length <= 128 &&
  /^[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)+$/.test(value);

const capabilityVersion = (value: unknown): value is string =>
  typeof value === "string" &&
  value.length <= 64 &&
  /^[A-Za-z0-9.+_-]+$/.test(value);

const installationLimit = 16;
const inputKeys = ["type", "id", "label", "required"];
const installationText = (value: unknown, limit: number): value is string =>
  safeText(value, limit) && !/[<>]|:\/\/|javascript:|data:/iu.test(value);
const reservedInstallationIds = new Set([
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
const installationId = (id: unknown): id is string =>
  typeof id === "string" &&
  /^[a-z][a-z0-9_]{0,47}$/.test(id) &&
  !reservedInstallationIds.has(id) &&
  !/(password|passwd|passphrase|token|secret|credential|api_key|apikey|private_key|privatekey|oauth)/.test(
    id,
  );

const installationInteger = (value: unknown): value is number =>
  typeof value === "number" &&
  Number.isInteger(value) &&
  Math.abs(value) <= 1_000_000;

const parseInstallationInput = (
  value: unknown,
): InstallationInput | undefined => {
  if (
    !object(value) ||
    !installationId(value.id) ||
    !installationText(value.label, 128) ||
    typeof value.required !== "boolean"
  )
    return undefined;
  const { id, label, type, required, min, max, options } = value;
  const base = { id, label, required };
  if (
    type === "integer" &&
    keys(value, [...inputKeys, "min", "max"]) &&
    installationInteger(min) &&
    installationInteger(max) &&
    min <= max
  )
    return { ...base, type, min, max };
  if (
    type === "select" &&
    keys(value, [...inputKeys, "options"]) &&
    Array.isArray(options) &&
    options.length >= 2 &&
    options.length <= installationLimit &&
    options.every((option: unknown) => installationText(option, 64)) &&
    new Set(options).size === options.length
  )
    return { ...base, type, options };
  if (!keys(value, inputKeys)) return undefined;
  if (type === "boolean") return { ...base, type };
  if (type === "text") return { ...base, type };
  return undefined;
};

const parseInstallation = (
  record: unknown,
): MarketplaceInstallation | undefined => {
  if (
    !object(record) ||
    !keys(record, ["version", "inputs", "dependencies", "outputs"]) ||
    record.version !== 1 ||
    !Array.isArray(record.inputs) ||
    !Array.isArray(record.dependencies) ||
    !Array.isArray(record.outputs) ||
    record.inputs.length > installationLimit ||
    record.dependencies.length > installationLimit ||
    record.outputs.length > installationLimit ||
    !(
      record.inputs.length +
      record.dependencies.length +
      record.outputs.length
    ) ||
    !record.outputs.every((output: unknown) => installationText(output, 256))
  )
    return undefined;
  const inputs = new Map<string, InstallationInput>();
  for (const input of record.inputs) {
    const field = parseInstallationInput(input);
    if (!field || inputs.has(field.id)) return undefined;
    inputs.set(field.id, field);
  }
  const dependencies = new Map<string, InstallationDependency>();
  for (const dependency of record.dependencies) {
    if (
      !object(dependency) ||
      !keys(dependency, ["capabilityId", "version"]) ||
      !capabilityIdentifier(dependency.capabilityId) ||
      !capabilityVersion(dependency.version) ||
      dependencies.has(dependency.capabilityId)
    )
      return undefined;
    dependencies.set(dependency.capabilityId, {
      capabilityId: dependency.capabilityId,
      version: dependency.version,
    });
  }
  return {
    version: 1,
    inputs: Array.from(inputs.values()),
    dependencies: Array.from(dependencies.values()),
    outputs: record.outputs,
  };
};

const validInstallationValue = (
  input: InstallationInput,
  value: unknown,
): value is InstallationPrimitive => {
  switch (input.type) {
    case "integer":
      return (
        installationInteger(value) && value >= input.min && value <= input.max
      );
    case "select":
      return typeof value === "string" && input.options.includes(value);
    case "boolean":
      return typeof value === "boolean";
    case "text":
      return installationText(value, 128);
  }
};

const parseInstallationParameters = (
  metadata: MarketplaceMetadata,
  parameters: unknown,
): InstallationParameters | undefined => {
  if (!object(parameters)) return undefined;
  const inputs = metadata.installation?.inputs ?? [];
  if (
    !keys(
      parameters,
      inputs.map((input) => input.id),
    )
  )
    return undefined;

  const values: InstallationParameters = {};
  for (const input of inputs) {
    if (!Object.hasOwn(parameters, input.id)) {
      if (input.required) return undefined;
      continue;
    }
    const value = parameters[input.id];
    if (!validInstallationValue(input, value)) return undefined;
    values[input.id] = value;
  }
  return values;
};

/** Check an explicit parameter replacement against the approved release schema. */
export const validInstallationParameters = (
  metadata: MarketplaceMetadata,
  parameters: InstallationParameters,
): boolean => parseInstallationParameters(metadata, parameters) !== undefined;

const parseMetadata = async (
  value: unknown,
): Promise<MarketplaceMetadata | undefined> => {
  if (
    !object(value) ||
    !keys(value, [
      "name",
      "description",
      "publisher",
      "origin",
      "icon",
      "readme",
      "configurationRequired",
      "illustrations",
      "installation",
      ...textProperties,
      ...listProperties,
    ]) ||
    !safeText(value.name, 128) ||
    !safeText(value.description, 2048) ||
    !safeText(value.publisher, 128) ||
    (value.origin !== "official" &&
      value.origin !== "third_party" &&
      value.origin !== "community")
  )
    return undefined;

  const metadata: MarketplaceMetadata = {
    name: value.name,
    description: value.description,
    publisher: value.publisher,
    origin: value.origin,
  };
  if (value.icon !== undefined) {
    if (
      value.icon !== "settings" &&
      value.icon !== "document" &&
      value.icon !== "data" &&
      value.icon !== "connection" &&
      value.icon !== "chart"
    )
      return undefined;
    metadata.icon = value.icon;
  }
  for (const property of textProperties) {
    const item = value[property];
    if (item === undefined) continue;
    if (!safeText(item, property === "compatibility" ? 256 : 128))
      return undefined;
    metadata[property] = item;
  }
  for (const property of listProperties) {
    const list = value[property];
    if (list === undefined) continue;
    if (!textList(list)) return undefined;
    metadata[property] = list;
  }
  if (value.readme !== undefined) {
    if (!markdownText(value.readme)) return undefined;
    metadata.readme = value.readme;
  }
  if (value.configurationRequired !== undefined) {
    if (typeof value.configurationRequired !== "boolean") return undefined;
    metadata.configurationRequired = value.configurationRequired;
  }
  if (value.installation !== undefined) {
    const installation = parseInstallation(value.installation);
    if (!installation) return undefined;
    metadata.installation = installation;
  }
  if (value.illustrations !== undefined) {
    if (!Array.isArray(value.illustrations) || value.illustrations.length > 8)
      return undefined;
    const parsed = await Promise.all(
      value.illustrations.map(parseIllustration),
    );
    const unique = new Map<string, MarketplaceIllustration>();
    for (const image of parsed)
      if (image && !unique.has(image.sha256)) unique.set(image.sha256, image);
    metadata.illustrations = Array.from(unique.values());
  }
  return metadata;
};

const parseRelease = async (
  value: unknown,
): Promise<MarketplaceRelease | undefined> => {
  if (
    !object(value) ||
    !keys(value, [
      "capabilityId",
      "version",
      "revision",
      "installationId",
      "installationVersion",
      "state",
      "canManage",
      "marketplace",
      "releaseSha256",
      "parameters",
    ])
  )
    return undefined;
  const {
    capabilityId,
    version,
    revision,
    state,
    canManage,
    releaseSha256,
    installationId,
    installationVersion,
  } = value;
  if (
    !capabilityIdentifier(capabilityId) ||
    !capabilityVersion(version) ||
    (releaseSha256 !== undefined &&
      (typeof releaseSha256 !== "string" ||
        !digestPattern.test(releaseSha256))) ||
    (revision != null &&
      (typeof revision !== "string" ||
        !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(revision))) ||
    (state !== "available" &&
      state !== "active" &&
      state !== "disabled" &&
      state !== "unapproved") ||
    (state === "active" && !revision) ||
    ((installationId !== undefined || installationVersion !== undefined) &&
      ((state !== "active" && state !== "disabled") ||
        !revision ||
        typeof installationId !== "string" ||
        !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(installationId) ||
        !capabilityVersion(installationVersion))) ||
    typeof canManage !== "boolean"
  )
    return undefined;
  const serialized = JSON.stringify(value.marketplace);
  if (!serialized || utf8.encode(serialized).byteLength > MAX_METADATA)
    return undefined;
  const marketplace = await parseMetadata(value.marketplace);
  if (!marketplace) return undefined;
  let parameters: InstallationParameters | undefined;
  if (value.parameters !== undefined) {
    if (!canManage || (state !== "active" && state !== "disabled"))
      return undefined;
    parameters = parseInstallationParameters(marketplace, value.parameters);
    if (!parameters) return undefined;
  }
  return {
    capabilityId,
    version,
    revision: revision?.toLowerCase(),
    installationId,
    installationVersion,
    state,
    canManage,
    marketplace,
    releaseSha256,
    parameters,
  };
};

/** Decode permission-scoped metadata without retaining raw or conflicting rows. */
export const parsePluginMarketplace = async (
  payload: unknown,
): Promise<MarketplaceRelease[]> => {
  try {
    const serialized =
      typeof payload === "string" ? payload : JSON.stringify(payload);
    if (!serialized || serialized.length > MAX_ENVELOPE) return [];
    const rows: unknown = JSON.parse(serialized);
    if (!Array.isArray(rows) || rows.length > 256) return [];
    const releases = await Promise.all(rows.map(parseRelease));
    const byIdentity = new Map<string, MarketplaceRelease | null>();
    for (const release of releases) {
      if (!release) continue;
      const key = `${release.capabilityId}@${release.version}`;
      byIdentity.set(key, byIdentity.has(key) ? null : release);
    }
    return Array.from(byIdentity.values()).filter((value) => value !== null);
  } catch {
    return [];
  }
};

type TextStructure =
  | "p"
  | "h3"
  | "h4"
  | "h5"
  | "ul"
  | "ol"
  | "li"
  | "blockquote"
  | "table"
  | "thead"
  | "tbody"
  | "tr"
  | "th"
  | "td"
  | "em"
  | "strong"
  | "s";

export type MarketplaceDocumentNode =
  | { kind: "text" | "code" | "pre"; text: string }
  | { kind: "br" | "hr" }
  | { kind: "illustration"; sha256: string; alt: string }
  | {
      kind: "link";
      href: string;
      hostname: string;
      children: MarketplaceDocumentNode[];
    }
  | { kind: TextStructure; children: MarketplaceDocumentNode[] };

const markdown = new MarkdownIt({
  html: false,
  linkify: false,
  typographer: false,
});
const structure: ReadonlyMap<string, TextStructure> = new Map([
  ["p", "p"],
  ["h1", "h3"],
  ["h2", "h4"],
  ["h3", "h5"],
  ["h4", "h5"],
  ["h5", "h5"],
  ["h6", "h5"],
  ["ul", "ul"],
  ["ol", "ol"],
  ["li", "li"],
  ["blockquote", "blockquote"],
  ["table", "table"],
  ["thead", "thead"],
  ["tbody", "tbody"],
  ["tr", "tr"],
  ["th", "th"],
  ["td", "td"],
  ["em", "em"],
  ["strong", "strong"],
  ["s", "s"],
]);

const external = (href: string, origin?: string): URL | undefined => {
  if (!href.startsWith("https://") || href.length > 2048) return undefined;
  try {
    const url = new URL(href);
    if (
      url.protocol !== "https:" ||
      url.username ||
      url.password ||
      url.origin === origin ||
      (origin && new URL(origin).hostname === url.hostname)
    )
      return undefined;
    return url;
  } catch {
    return undefined;
  }
};

/** Parse documents into a closed set of Vue-rendered nodes and immutable illustration references. */
export const parseMarketplaceMarkdown = (
  input: string,
  origin?: string,
): MarketplaceDocumentNode[] => {
  if (!markdownText(input)) return [];
  let budget = 2000;
  const walk = (
    tokens: readonly Token[],
    depth: number,
  ): MarketplaceDocumentNode[] => {
    if (depth > 8) throw new Error("Documentation nesting limit");
    const result: MarketplaceDocumentNode[] = [];
    let index = 0;
    while (index < tokens.length) {
      const token = tokens[index++];
      if (!token || --budget < 0) throw new Error("Documentation node limit");
      if (token.nesting === 1) {
        const first = index;
        let level = 1;
        while (index < tokens.length && level > 0) {
          level += tokens[index++]?.nesting ?? 0;
        }
        if (level !== 0) throw new Error("Unbalanced documentation");
        const children = walk(tokens.slice(first, index - 1), depth + 1);
        const kind = structure.get(token.tag);
        const href = token.type === "link_open" ? token.attrGet("href") : null;
        const link =
          typeof href === "string" ? external(href, origin) : undefined;
        if (kind) result.push({ kind, children });
        else if (link)
          result.push({
            kind: "link",
            href: link.href,
            hostname: link.hostname,
            children,
          });
        else result.push(...children);
      } else if (token.type === "inline") {
        result.push(...walk(token.children ?? [], depth + 1));
      } else if (token.type === "image") {
        const source = token.attrGet("src");
        const sha256 =
          typeof source === "string"
            ? source.match(/^sha256:([a-f0-9]{64})$/)?.[1]
            : undefined;
        result.push(
          sha256
            ? { kind: "illustration", sha256, alt: token.content }
            : { kind: "text", text: token.content },
        );
      } else if (token.type === "fence" || token.type === "code_block") {
        result.push({ kind: "pre", text: token.content });
      } else if (token.type === "code_inline" || token.type === "text") {
        result.push({
          kind: token.type === "text" ? "text" : "code",
          text: token.content,
        });
      } else if (token.type === "hr") {
        result.push({ kind: "hr" });
      } else if (token.type === "softbreak" || token.type === "hardbreak") {
        result.push({ kind: "br" });
      }
    }
    return result;
  };
  try {
    return walk(markdown.parse(input, {}), 0);
  } catch {
    return [];
  }
};
