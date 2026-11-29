import { parseActivity } from "./pengolo-activity-codec.ts";
import type {
  ActivityProjection,
  EmailProposal,
  PythonExecution,
  ToolActivity,
  UsageActivity,
  VisibleQuestion,
  VisibleTask,
  WarningSource,
  WebSite,
} from "../types/pengolo-activity.ts";

export function projectActivities(
  events: readonly { sequence: number; kind: string; content: string }[],
): ActivityProjection {
  const tools = new Map<string, ToolActivity>();
  let usage: UsageActivity | null = null;
  const tasks = new Map<string, VisibleTask>();
  const questions = new Map<string, VisibleQuestion>();
  const resolved = new Map<string, boolean>();
  const emails = new Map<string, EmailProposal>();
  const warnings = new Set<WarningSource>();
  const python = new Map<string, PythonExecution>();
  let phase: ActivityProjection["phase"] = null;
  let billing: ActivityProjection["billing"] = null;
  const ordered = [...events]
    .filter((event) => event.kind === "activity")
    .sort((a, b) => a.sequence - b.sequence);
  const seen = new Set<number>();
  for (const event of ordered) {
    if (seen.has(event.sequence)) continue;
    seen.add(event.sequence);
    const activity = parseActivity(event.content);
    if (!activity) continue;
    if (activity.type === "usage") {
      usage = activity;
      continue;
    }
    if (activity.type === "tool_status") {
      tools.set(activity.id, activity);
      if (tools.size > 64) {
        const finished = [...tools.values()].find(
          (tool) => tool.status !== "started",
        );
        const oldest = finished?.id ?? tools.keys().next().value;
        if (oldest) tools.delete(oldest);
      }
      continue;
    }
    if (activity.type === "web_research") continue;
    if (activity.type === "email_draft") {
      if (emails.size < 8 && !emails.has(activity.id))
        emails.set(activity.id, activity);
      continue;
    }
    if (activity.type === "python") {
      let execution = python.get(activity.id);
      if (!execution) {
        if (python.size >= 32) continue;
        execution = {
          id: activity.id,
          code: "",
          output: "",
          image: "",
          status: "running",
        };
        python.set(activity.id, execution);
      }
      if (activity.channel === "status") {
        execution.status = activity.data;
      } else {
        const maximum =
          activity.channel === "code"
            ? 16384
            : activity.channel === "image"
              ? 174764
              : 131072;
        if (
          execution[activity.channel].length + activity.data.length <=
          maximum
        )
          execution[activity.channel] += activity.data;
        else execution.status = "failed";
      }
    } else if (activity.type === "billing") billing = activity;
    else if (activity.type === "warning") warnings.add(activity.source);
    else if (activity.type === "phase") phase = activity;
    else if (activity.type === "plan") {
      const key = `${activity.agent_id ?? "orchestrator"}:${activity.task.id}`;
      if (activity.operation === "delete") tasks.delete(key);
      else if (tasks.has(key) || tasks.size < 64)
        tasks.set(key, { ...activity.task, key, agentId: activity.agent_id });
    } else if (activity.type === "question") {
      if (questions.has(activity.id) || questions.size < 32)
        questions.set(activity.id, {
          id: activity.id,
          questions: activity.questions,
          resolved: resolved.has(activity.id),
          cancelled: resolved.get(activity.id) ?? false,
        });
    } else {
      if (resolved.has(activity.id) || resolved.size < 32)
        resolved.set(activity.id, activity.cancelled);
      const pending = questions.get(activity.id);
      if (pending)
        questions.set(activity.id, {
          ...pending,
          resolved: true,
          cancelled: activity.cancelled,
        });
    }
  }
  return {
    usage,
    tools: [...tools.values()],
    billing,
    python: [...python.values()],
    emails: [...emails.values()],
    warnings: [...warnings],
    phase,
    tasks: [...tasks.values()],
    questions: [...questions.values()],
  };
}

/** Replay may repeat a tool result; only distinct searches contribute site counts. */
export function webResearchSites(
  events: readonly { kind: string; content: string }[],
): WebSite[] {
  const searches = new Set<string>();
  const sites = new Map<string, WebSite>();
  for (const event of events) {
    if (event.kind !== "activity") continue;
    const activity = parseActivity(event.content);
    if (
      activity?.type !== "web_research" ||
      searches.has(activity.id) ||
      searches.size >= 32
    )
      continue;
    searches.add(activity.id);
    for (const site of activity.sites) {
      const host = new URL(site.origin).hostname;
      const previous = sites.get(host);
      if (previous) previous.result_count += site.result_count;
      else sites.set(host, { ...site });
    }
  }
  return [...sites.values()].sort(
    (a, b) =>
      b.result_count - a.result_count || a.origin.localeCompare(b.origin),
  );
}
