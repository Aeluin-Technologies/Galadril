import { hasAsciiControl } from "#shared/text.ts";
import { warningSources } from "../types/pengolo-activity.ts";
import type {
  AgentActivity,
  AgentQuestion,
  EmailProposal,
  MailboxAddress,
  PlanTask,
  QuestionOption,
  TaskStatus,
  WebSite,
} from "../types/pengolo-activity.ts";

type ActivityFields = Readonly<Record<string, unknown>>;

const utf8 = new TextEncoder();
const mailboxSyntax =
  /^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$/;

function record(value: unknown): value is ActivityFields {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
function array(value: unknown): value is unknown[] {
  return Array.isArray(value);
}
function fields(value: ActivityFields, allowed: string[]): boolean {
  return Object.keys(value).every((key) => allowed.includes(key));
}
function text(value: unknown, maximum: number, minimum = 1): value is string {
  if (typeof value !== "string" || value.length > maximum * 2) return false;
  let count = 0;
  for (const _character of value) if (++count > maximum) return false;
  return count >= minimum;
}
function identifier(value: unknown): value is string {
  return (
    typeof value === "string" &&
    value.length > 0 &&
    value.length <= 128 &&
    /^[A-Za-z0-9_.-]+$/.test(value)
  );
}
function optionalId(value: unknown): value is string | null | undefined {
  return value == null || identifier(value);
}
function isMember<const Values extends readonly string[]>(
  value: unknown,
  values: Values,
): value is Values[number] {
  return values.some((candidate) => value === candidate);
}

function count(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function nonnegativeFinite(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0;
}

function isMailboxAddress(value: unknown): value is MailboxAddress {
  return (
    typeof value === "string" &&
    value.length <= 320 &&
    !hasAsciiControl(value) &&
    mailboxSyntax.test(value)
  );
}

function decodeRecipients(value: unknown): MailboxAddress[] | null {
  return array(value) && value.length <= 20 && value.every(isMailboxAddress)
    ? value
    : null;
}

const pythonStatuses = ["running", "completed", "failed"] as const;

function taskStatus(value: unknown): value is TaskStatus {
  return (
    typeof value === "string" &&
    ["pending", "in_progress", "completed", "cancelled", "blocked"].includes(
      value,
    )
  );
}
function planTask(value: unknown): PlanTask | null {
  if (
    !record(value) ||
    !fields(value, ["id", "content", "status", "active_form", "parent_id"]) ||
    !identifier(value.id) ||
    !text(value.content, 2048) ||
    !taskStatus(value.status) ||
    !(value.active_form === undefined || text(value.active_form, 2048, 0)) ||
    !optionalId(value.parent_id)
  )
    return null;
  return {
    id: value.id,
    content: value.content,
    status: value.status,
    active_form: value.active_form ?? "",
    parent_id: value.parent_id ?? null,
  };
}
function question(value: unknown): AgentQuestion | null {
  if (
    !record(value) ||
    !fields(value, ["header", "question", "options", "multi_select"]) ||
    !text(value.header, 25) ||
    !text(value.question, 500) ||
    !array(value.options) ||
    value.options.length < 2 ||
    value.options.length > 6 ||
    !(
      value.multi_select === undefined ||
      typeof value.multi_select === "boolean"
    )
  )
    return null;
  const options: QuestionOption[] = [];
  for (const option of value.options) {
    if (
      !record(option) ||
      !fields(option, ["label", "description"]) ||
      !text(option.label, 50) ||
      !(option.description == null || text(option.description, 200, 0))
    )
      return null;
    options.push({
      label: option.label,
      description: option.description ?? null,
    });
  }
  if (new Set(options.map((option) => option.label)).size !== options.length)
    return null;
  return {
    header: value.header,
    question: value.question,
    options,
    multi_select: value.multi_select === true,
  };
}

function replySource(value: unknown): EmailProposal["reply_source"] | null {
  if (value == null) return undefined;
  if (!record(value) || !fields(value, ["account", "message"])) return null;
  const { account, message } = value;
  if (typeof account !== "string" || typeof message !== "string") return null;
  if (!/^[a-f0-9]{32}$/.test(account) || !/^[a-f0-9]{32}$/.test(message))
    return null;
  return { account, message };
}

function decodeToolStatus(
  value: ActivityFields,
): Extract<AgentActivity, { type: "tool_status" }> | null {
  if (
    !fields(value, ["type", "id", "name", "status"]) ||
    !identifier(value.id) ||
    !identifier(value.name) ||
    !isMember(value.status, ["started", "completed", "failed"])
  )
    return null;
  return {
    type: "tool_status",
    id: value.id,
    name: value.name,
    status: value.status,
  };
}

function decodeUsage(
  value: ActivityFields,
): Extract<AgentActivity, { type: "usage" }> | null {
  if (
    !fields(value, [
      "type",
      "requests",
      "tool_calls",
      "input_tokens",
      "output_tokens",
      "elapsed_seconds",
      "cost_usd",
      "stop_reason",
    ])
  )
    return null;
  if (
    !count(value.requests) ||
    !count(value.tool_calls) ||
    !count(value.input_tokens) ||
    !count(value.output_tokens) ||
    !nonnegativeFinite(value.elapsed_seconds) ||
    !(value.cost_usd === null || nonnegativeFinite(value.cost_usd)) ||
    !(
      value.stop_reason === null ||
      isMember(value.stop_reason, ["budget", "timeout", "error"])
    )
  )
    return null;
  return {
    type: "usage",
    requests: value.requests,
    tool_calls: value.tool_calls,
    input_tokens: value.input_tokens,
    output_tokens: value.output_tokens,
    elapsed_seconds: value.elapsed_seconds,
    cost_usd: value.cost_usd,
    stop_reason: value.stop_reason,
  };
}

function decodeWebSite(value: unknown): WebSite | null {
  if (
    !record(value) ||
    !fields(value, ["origin", "result_count"]) ||
    typeof value.origin !== "string" ||
    value.origin.length > 300 ||
    !/^https?:\/\/(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}$/.test(
      value.origin,
    ) ||
    /\.(?:local|localhost|internal|invalid|test|lan|home|localdomain|example)$/.test(
      value.origin,
    ) ||
    !count(value.result_count) ||
    value.result_count < 1 ||
    value.result_count > 8
  )
    return null;
  return { origin: value.origin, result_count: value.result_count };
}

function decodeWebResearch(
  value: ActivityFields,
): Extract<AgentActivity, { type: "web_research" }> | null {
  if (
    !fields(value, ["type", "id", "sites"]) ||
    !identifier(value.id) ||
    !array(value.sites) ||
    value.sites.length < 1 ||
    value.sites.length > 8
  )
    return null;
  const sites = new Map<string, WebSite>();
  let resultCount = 0;
  for (const item of value.sites) {
    const site = decodeWebSite(item);
    if (!site || sites.has(site.origin)) return null;
    resultCount += site.result_count;
    if (resultCount > 8) return null;
    sites.set(site.origin, site);
  }
  return { type: "web_research", id: value.id, sites: [...sites.values()] };
}

function decodeEmailDraft(
  value: ActivityFields,
): Extract<AgentActivity, { type: "email_draft" }> | null {
  if (
    !fields(value, [
      "type",
      "id",
      "to",
      "cc",
      "bcc",
      "subject",
      "body",
      "reply_source",
    ]) ||
    !identifier(value.id) ||
    !text(value.subject, 998) ||
    hasAsciiControl(value.subject) ||
    !text(value.body, 16384)
  )
    return null;
  const to = decodeRecipients(value.to);
  const cc = decodeRecipients(value.cc);
  const bcc = decodeRecipients(value.bcc);
  if (!to?.length || !cc || !bcc) return null;

  const source = replySource(value.reply_source);
  if (source === null) return null;
  return {
    type: "email_draft",
    id: value.id,
    to,
    cc,
    bcc,
    subject: value.subject,
    body: value.body,
    ...(source ? { reply_source: source } : {}),
  };
}

function decodeBilling(
  value: ActivityFields,
): Extract<AgentActivity, { type: "billing" }> | null {
  if (
    !fields(value, ["type", "provider", "reason"]) ||
    !isMember(value.provider, ["chatgpt", "api"]) ||
    !isMember(value.reason, [
      "connected",
      "not_connected",
      "quota",
      "model_unavailable",
    ])
  )
    return null;
  return {
    type: "billing",
    provider: value.provider,
    reason: value.reason,
  };
}

function decodePython(
  value: ActivityFields,
): Extract<AgentActivity, { type: "python" }> | null {
  if (
    !fields(value, ["type", "id", "channel", "data"]) ||
    !identifier(value.id) ||
    !isMember(value.channel, ["code", "output", "image", "status"]) ||
    typeof value.data !== "string"
  )
    return null;
  const { id, channel, data } = value;
  if (channel === "status") {
    return isMember(data, pythonStatuses)
      ? { type: "python", id, channel, data }
      : null;
  }

  const valid =
    channel === "image"
      ? data.length <= 2048 && /^[A-Za-z0-9+/]*={0,2}$/.test(data)
      : text(data, 256, 0);
  return valid ? { type: "python", id, channel, data } : null;
}

function decodeWarning(
  value: ActivityFields,
): Extract<AgentActivity, { type: "warning" }> | null {
  if (
    !fields(value, ["type", "source"]) ||
    !isMember(value.source, warningSources)
  )
    return null;
  return { type: "warning", source: value.source };
}

function decodePhase(
  value: ActivityFields,
): Extract<AgentActivity, { type: "phase" }> | null {
  if (
    !fields(value, ["type", "phase", "agent_id"]) ||
    !isMember(value.phase, [
      "thinking",
      "writing",
      "tool",
      "agent",
      "waiting",
    ]) ||
    !optionalId(value.agent_id)
  )
    return null;
  return {
    type: "phase",
    phase: value.phase,
    agent_id: value.agent_id ?? null,
  };
}

function decodePlan(
  value: ActivityFields,
): Extract<AgentActivity, { type: "plan" }> | null {
  if (
    !fields(value, ["type", "operation", "agent_id", "task"]) ||
    (value.operation !== "upsert" && value.operation !== "delete") ||
    !optionalId(value.agent_id)
  )
    return null;
  const task = planTask(value.task);
  return task
    ? {
        type: "plan",
        operation: value.operation,
        agent_id: value.agent_id ?? null,
        task,
      }
    : null;
}

function decodeQuestion(
  value: ActivityFields,
): Extract<AgentActivity, { type: "question" }> | null {
  if (
    !fields(value, ["type", "id", "questions"]) ||
    !identifier(value.id) ||
    !array(value.questions) ||
    value.questions.length < 1 ||
    value.questions.length > 10
  )
    return null;
  const questions: AgentQuestion[] = [];
  for (const item of value.questions) {
    const parsed = question(item);
    if (!parsed) return null;
    questions.push(parsed);
  }
  if (new Set(questions.map((item) => item.header)).size !== questions.length)
    return null;
  return { type: "question", id: value.id, questions };
}

function decodeQuestionResolved(
  value: ActivityFields,
): Extract<AgentActivity, { type: "question_resolved" }> | null {
  if (
    !fields(value, ["type", "id", "cancelled"]) ||
    !identifier(value.id) ||
    typeof value.cancelled !== "boolean"
  )
    return null;
  return {
    type: "question_resolved",
    id: value.id,
    cancelled: value.cancelled,
  };
}

/** Decode a bounded wire event into a display-safe activity contract. */
export function parseActivity(content: string): AgentActivity | null {
  if (content.length > 65536 || utf8.encode(content).byteLength > 65536)
    return null;
  let value: unknown;
  try {
    value = JSON.parse(content);
  } catch {
    return null;
  }
  if (!record(value)) return null;
  switch (value.type) {
    case "tool_status":
      return decodeToolStatus(value);
    case "usage":
      return decodeUsage(value);
    case "web_research":
      return decodeWebResearch(value);
    case "email_draft":
      return decodeEmailDraft(value);
    case "billing":
      return decodeBilling(value);
    case "python":
      return decodePython(value);
    case "warning":
      return decodeWarning(value);
    case "phase":
      return decodePhase(value);
    case "plan":
      return decodePlan(value);
    case "question":
      return decodeQuestion(value);
    case "question_resolved":
      return decodeQuestionResolved(value);
    default:
      return null;
  }
}
