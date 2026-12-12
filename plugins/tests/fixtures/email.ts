const hasControlCharacter = (value: string): boolean => {
  for (let index = 0; index < value.length; index++) {
    if (value.charCodeAt(index) < 32) return true;
  }
  return false;
};

/** Connection views deliberately contain no credential values. */
export const emailRights = [
  "view",
  "read",
  "use",
  "edit",
  "delete",
  "reveal",
  "share",
  "send",
  "approve",
  "automate",
] as const;
export type EmailRight = (typeof emailRights)[number];
export type EmailAccountAction =
  "test" | "edit" | "servers" | "collection" | "access" | "reveal" | "delete";
const accountActionRights: readonly (readonly [
  EmailAccountAction,
  EmailRight,
])[] = [
  ["edit", "edit"],
  ["reveal", "reveal"],
];
export function emailAccountActions(
  rights: readonly EmailRight[],
  context: "identity" | "servers" | "management" = "identity",
): EmailAccountAction[] {
  const actions: readonly (readonly [EmailAccountAction, EmailRight])[] =
    context === "servers"
      ? [
          ["test", "use"],
          ["servers", "edit"],
        ]
      : context === "management"
        ? [
            ["access", "share"],
            ["delete", "delete"],
          ]
        : accountActionRights;
  return actions
    .filter(([, right]) => rights.includes(right))
    .map(([action]) => action);
}
export const emailSmtpPorts = [
  465, 587, 2525, 8025, 25, 80, 8465, 443,
] as const;
export type EmailSmtpPort = (typeof emailSmtpPorts)[number];
export const emailSmtpOptions = emailSmtpPorts.map((port) => ({
  value: String(port),
  label: `${[465, 8465, 443].includes(port) ? "TLS" : "STARTTLS"} (${port})`,
}));
export function parseSmtpPort(value: unknown): EmailSmtpPort {
  const port = emailSmtpPorts.find((port) => port === value);
  if (port === undefined) throw new Error("EMAIL_RESPONSE_INVALID");
  return port;
}
export interface EmailConfig {
  name: string;
  sender_name?: string;
  address: string;
  imap_host: string;
  imap_port: 993;
  smtp_host: string;
  smtp_port: EmailSmtpPort;
  folders: string[];
  enabled: boolean;
  ingest: boolean;
  poll_seconds: number;
  initial_sync: "new" | "all";
}
export interface EmailAccount {
  id: string;
  revision: number;
  config: EmailConfig;
  rights: EmailRight[];
  has_credentials: boolean;
  sync_status: string;
  sending_status?: "not_checked" | "verified" | "authentication_failed";
  last_sync: number;
  can_manage_access: boolean;
}
export interface EmailAttachment {
  name: string;
  content_type: string;
  content: string;
}
export interface EmailMessage {
  id: string;
  sequence: number;
  label: string;
  folder: string;
  message: {
    reference?: string;
    thread_reference?: string;
    thread_number?: number;
    message_id: string;
    sender: string;
    recipients: string[];
    subject: string;
    date: string;
    body: string;
    references: string;
    reply_allowed: boolean;
    attachments: EmailAttachment[];
  };
}
export interface EmailDraftContent {
  track_opens?: boolean;
  reference?: string;
  to: string[];
  cc: string[];
  bcc?: string[];
  subject: string;
  body: string;
  reply_to_message_id: string;
  references: string;
  attachments: EmailAttachment[];
}

export const defaultEmailSignature = "";
const signatureEntities: Readonly<Record<string, string>> = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
};

export function renderEmailSignature(
  template: string,
  fields: Readonly<Record<string, string>>,
): string {
  return template.replace(
    /\{\{\s*([a-z_]+)\s*\}\}/g,
    (placeholder, name: string) => {
      const value = fields[name];
      return typeof value === "string"
        ? value.replace(
            /[&<>"']/g,
            (character) => signatureEntities[character] ?? character,
          )
        : placeholder;
    },
  );
}
export interface EmailDraft {
  id: string;
  revision: number;
  status: string;
  content: EmailDraftContent;
  delivery_id: string;
  automatic: boolean;
}
export interface EmailProfile {
  pipeline?: { pipeline_id: string; revision_id: string } | null;
  track_opens?: boolean;
  model: string;
  fallbacks: string[];
  prompt: string;
  skill_ids: string[];
  language: string;
  tone: string;
  signature: string;
  mode: "draft" | "approval" | "automatic";
  allowed_senders: string[];
  daily_limit: number;
  sender_daily_limit: number | null;
  one_reply_per_thread: boolean;
}

export function decoded(value: unknown): unknown {
  return typeof value === "string" ? JSON.parse(value) : value;
}
export function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value))
    throw new Error("EMAIL_RESPONSE_INVALID");
  return Object.fromEntries(Object.entries(value));
}
export function text(value: unknown): string {
  if (typeof value !== "string") throw new Error("EMAIL_RESPONSE_INVALID");
  return value;
}
export function number(value: unknown): number {
  if (typeof value !== "number" || !Number.isFinite(value))
    throw new Error("EMAIL_RESPONSE_INVALID");
  return value;
}
export function flag(value: unknown): boolean {
  if (typeof value !== "boolean") throw new Error("EMAIL_RESPONSE_INVALID");
  return value;
}
export function texts(value: unknown): string[] {
  if (!Array.isArray(value)) throw new Error("EMAIL_RESPONSE_INVALID");
  return value.map(text);
}
export function rows(value: unknown): unknown[] {
  const result = decoded(value);
  if (!Array.isArray(result)) throw new Error("EMAIL_RESPONSE_INVALID");
  return result;
}
export function parseAccounts(value: unknown): EmailAccount[] {
  return rows(value).map((item) => {
    const row = object(item),
      config = object(row.config),
      rights = texts(row.rights);
    if (
      Object.keys(row).some((key) =>
        /secret|password|username|token/i.test(key),
      ) ||
      "credentials" in row ||
      Object.keys(config).some((key) =>
        /secret|password|username|token|credentials/i.test(key),
      )
    )
      throw new Error("EMAIL_RESPONSE_INVALID");
    const validated: EmailRight[] = [];
    const sending = row.sending_status ?? "not_checked";
    if (
      sending !== "not_checked" &&
      sending !== "verified" &&
      sending !== "authentication_failed"
    )
      throw new Error("EMAIL_RESPONSE_INVALID");
    for (const right of rights) {
      const known = emailRights.find((candidate) => candidate === right);
      if (!known) throw new Error("EMAIL_RESPONSE_INVALID");
      validated.push(known);
    }
    const imap = number(config.imap_port),
      smtp = parseSmtpPort(config.smtp_port ?? 465);
    if (imap !== 993) throw new Error("EMAIL_RESPONSE_INVALID");
    const initial = config.initial_sync ?? "new";
    if (initial !== "new" && initial !== "all")
      throw new Error("EMAIL_RESPONSE_INVALID");
    return {
      can_manage_access:
        row.can_manage_access === undefined
          ? false
          : flag(row.can_manage_access),
      id: text(row.id),
      revision: number(row.revision),
      rights: validated,
      has_credentials: flag(row.has_credentials),
      sync_status: text(row.sync_status),
      sending_status: sending,
      last_sync: number(row.last_sync),
      config: {
        name: text(config.name),
        sender_name: text(config.sender_name ?? ""),
        address: text(config.address),
        imap_host: text(config.imap_host ?? ""),
        imap_port: imap,
        smtp_host: text(config.smtp_host ?? ""),
        smtp_port: smtp,
        folders: texts(config.folders),
        enabled: flag(config.enabled),
        ingest: flag(config.ingest),
        poll_seconds: number(config.poll_seconds),
        initial_sync: initial,
      },
    };
  });
}
export function can(account: EmailAccount, right: EmailRight): boolean {
  return account.rights.includes(right);
}
export function connectionUpdate(
  account: EmailAccount,
  username: string,
  password: string,
) {
  if (username && !password) throw new Error("EMAIL_CREDENTIALS_INCOMPLETE");
  return {
    operation: "update",
    account: account.id,
    revision: account.revision,
    config: account.config,
    ...(password
      ? { credentials: { password, ...(username ? { username } : {}) } }
      : {}),
  };
}
export function attachments(value: unknown): EmailAttachment[] {
  if (!Array.isArray(value)) throw new Error("EMAIL_RESPONSE_INVALID");
  return value.map((item) => {
    const row = object(item);
    return {
      name: text(row.name),
      content_type: text(row.content_type),
      content: text(row.content),
    };
  });
}
export function parseMessages(value: unknown): EmailMessage[] {
  return rows(value).map((item) => {
    const row = object(item),
      message = object(row.message);
    return {
      id: text(row.id),
      sequence: number(row.sequence),
      label: text(row.label),
      folder: text(row.folder),
      message: {
        reference:
          typeof message.reference === "string" ? message.reference : undefined,
        thread_reference:
          typeof message.thread_reference === "string"
            ? message.thread_reference
            : undefined,
        thread_number:
          typeof message.thread_number === "number"
            ? message.thread_number
            : undefined,
        message_id: text(message.message_id),
        sender: text(message.sender),
        recipients: texts(message.recipients),
        subject: text(message.subject),
        date: text(message.date),
        body: text(message.body),
        references: text(message.references),
        reply_allowed: flag(message.reply_allowed),
        attachments: attachments(message.attachments),
      },
    };
  });
}
export function parseMessagePage(value: unknown): {
  items: EmailMessage[];
  next_before: number;
  approximate_limited?: boolean;
} {
  const data = decoded(value);
  if (Array.isArray(data))
    return { items: parseMessages(data), next_before: 0 };
  const page = object(data);
  return {
    items: parseMessages(page.items),
    next_before: number(page.next_before),
    approximate_limited: page.approximate_limited === true,
  };
}
export function parseDrafts(value: unknown): EmailDraft[] {
  return rows(value).map((item) => {
    const row = object(item),
      content = object(row.content);
    return {
      id: text(row.id),
      revision: number(row.revision),
      status: text(row.status),
      delivery_id: text(row.delivery_id),
      automatic: flag(row.automatic),
      content: {
        track_opens: flag(content.track_opens ?? false),
        reference:
          typeof content.reference === "string" ? content.reference : undefined,
        to: texts(content.to),
        cc: texts(content.cc),
        bcc: texts(content.bcc ?? []),
        subject: text(content.subject),
        body: text(content.body),
        reply_to_message_id: text(content.reply_to_message_id),
        references: text(content.references),
        attachments: attachments(content.attachments),
      },
    };
  });
}
/** Pinned selections cannot become caller-selected URLs or silently follow later edits. */
function profilePipeline(value: unknown): EmailProfile["pipeline"] {
  if (value === undefined || value === null) return null;
  const row = object(value),
    pipeline_id = text(row.pipeline_id),
    revision_id = text(row.revision_id);
  if (
    !/^[A-Za-z0-9_-]{1,128}$/.test(pipeline_id) ||
    !/^[a-f0-9]{20,128}$/.test(revision_id)
  )
    throw new Error("EMAIL_RESPONSE_INVALID");
  return { pipeline_id, revision_id };
}
export function parseProfile(value: unknown): EmailProfile | null {
  const result = decoded(value);
  if (result === null) return null;
  const row = object(result),
    mode = text(row.mode);
  if (mode !== "draft" && mode !== "approval" && mode !== "automatic")
    throw new Error("EMAIL_RESPONSE_INVALID");
  return {
    pipeline: profilePipeline(row.pipeline),
    model: text(row.model),
    track_opens: flag(row.track_opens ?? false),
    fallbacks: texts(row.fallbacks),
    prompt: text(row.prompt),
    skill_ids: texts(row.skill_ids),
    language: text(row.language),
    tone: text(row.tone),
    signature: text(row.signature),
    mode,
    allowed_senders: texts(row.allowed_senders),
    daily_limit: number(row.daily_limit),
    sender_daily_limit:
      row.sender_daily_limit === null || row.sender_daily_limit === undefined
        ? null
        : number(row.sender_daily_limit),
    one_reply_per_thread:
      row.one_reply_per_thread === undefined
        ? false
        : flag(row.one_reply_per_thread),
  };
}

export type EmailDiscoveryStatus =
  "found" | "absent" | "unavailable" | "unsupported" | "blocked";
export interface EmailEndpoint {
  host: string;
  port: 993 | 465 | 587;
  security: "tls" | "starttls";
  priority: number;
  weight: number;
}
export interface EmailDiscoveryResult {
  domain: string;
  imap: EmailEndpoint[];
  smtp: EmailEndpoint[];
  imap_status: EmailDiscoveryStatus;
  smtp_status: EmailDiscoveryStatus;
  username?: "email" | "local_part" | "manual";
  oauth_provider?: "google" | "microsoft" | null;
}

export function parseDiscovery(value: unknown): EmailDiscoveryResult {
  const row = object(decoded(value));
  if (
    Object.keys(row).some(
      (key) =>
        ![
          "domain",
          "imap",
          "smtp",
          "imap_status",
          "smtp_status",
          "username",
          "oauth_provider",
        ].includes(key),
    )
  )
    throw new Error("EMAIL_RESPONSE_INVALID");
  const host = (value: unknown) => {
    const name = text(value);
    if (
      name.length > 253 ||
      !/^[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$/.test(name) ||
      !name.includes(".")
    )
      throw new Error("EMAIL_RESPONSE_INVALID");
    return name;
  };
  const status = (value: unknown): EmailDiscoveryStatus => {
    if (
      value !== "found" &&
      value !== "absent" &&
      value !== "unavailable" &&
      value !== "unsupported" &&
      value !== "blocked"
    )
      throw new Error("EMAIL_RESPONSE_INVALID");
    return value;
  };
  const endpoints = (value: unknown, incoming: boolean): EmailEndpoint[] => {
    if (!Array.isArray(value) || value.length > (incoming ? 32 : 64))
      throw new Error("EMAIL_RESPONSE_INVALID");
    return value.map((item) => {
      const entry = object(item),
        port = number(entry.port),
        security = entry.security;
      if (
        incoming
          ? port !== 993 || security !== "tls"
          : !(
              (port === 465 && security === "tls") ||
              (port === 587 && security === "starttls")
            )
      )
        throw new Error("EMAIL_RESPONSE_INVALID");
      if (
        (port !== 993 && port !== 465 && port !== 587) ||
        (security !== "tls" && security !== "starttls")
      )
        throw new Error("EMAIL_RESPONSE_INVALID");
      const priority = number(entry.priority),
        weight = number(entry.weight);
      if (
        !Number.isInteger(priority) ||
        !Number.isInteger(weight) ||
        priority < 0 ||
        priority > 65535 ||
        weight < 0 ||
        weight > 65535
      )
        throw new Error("EMAIL_RESPONSE_INVALID");
      return { host: host(entry.host), port, security, priority, weight };
    });
  };
  const imap = endpoints(row.imap, true),
    smtp = endpoints(row.smtp ?? [], false),
    imap_status = status(row.imap_status),
    smtp_status = status(row.smtp_status ?? "absent");
  if (
    imap.length > 0 !== (imap_status === "found") ||
    smtp.length > 0 !== (smtp_status === "found")
  )
    throw new Error("EMAIL_RESPONSE_INVALID");
  const username = row.username ?? "email";
  const oauth_provider = row.oauth_provider ?? null;
  if (
    (username !== "email" &&
      username !== "local_part" &&
      username !== "manual") ||
    (oauth_provider !== null &&
      oauth_provider !== "google" &&
      oauth_provider !== "microsoft")
  )
    throw new Error("EMAIL_RESPONSE_INVALID");
  return {
    domain: host(row.domain),
    imap,
    smtp,
    imap_status,
    smtp_status,
    username,
    oauth_provider,
  };
}

/** Mail settings accept DNS hostnames, never URL schemes, paths or credentials. */
export function mailHost(value: string): string {
  const input = value.trim().replace(/\.$/, "");
  if (/[\s/:@?#[\]\\]/.test(input)) throw new Error("EMAIL_HOST_INVALID");
  const hostname = new URL(`https://${input}`).hostname;
  const labels = hostname.split(".");
  if (
    hostname.length > 253 ||
    labels.length < 2 ||
    /^\d+\.\d+\.\d+\.\d+$/.test(hostname) ||
    !labels.every((label) =>
      /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label),
    )
  )
    throw new Error("EMAIL_HOST_INVALID");
  return hostname;
}
export function validMailHost(value: string): boolean {
  try {
    mailHost(value);
    return true;
  } catch {
    return false;
  }
}

export function signatureImageSource(value: string): string | null {
  if (
    value.length > 2048 ||
    /[\\\s]/u.test(value) ||
    hasControlCharacter(value)
  )
    return null;
  try {
    const url = new URL(value);
    const host = mailHost(url.hostname);
    if (
      url.protocol !== "https:" ||
      url.username ||
      url.password ||
      (url.port && url.port !== "443") ||
      /\.(?:local|localhost|internal)$|\.home\.arpa$/i.test(host) ||
      !/^[a-z][a-z0-9-]*$/i.test(host.split(".").at(-1) ?? "")
    )
      return null;
    return url.href;
  } catch {
    return null;
  }
}
