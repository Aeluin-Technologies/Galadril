import { parseActivity } from "./pengolo-activity-codec.ts";
import type {
  ActivityProjection,
  AgentActivity,
  EmailProposal,
  PythonActivity,
  PythonExecution,
  ToolActivity,
  UsageActivity,
  VisibleQuestion,
  VisibleTask,
  WarningSource,
  WebSite,
} from "../types/pengolo-activity.ts";

type ProjectionState = {
  usage: UsageActivity | null;
  tools: Map<string, ToolActivity>;
  billing: ActivityProjection["billing"];
  python: Map<string, PythonExecution>;
  emails: Map<string, EmailProposal>;
  warnings: Set<WarningSource>;
  phase: ActivityProjection["phase"];
  tasks: Map<string, VisibleTask>;
  questions: Map<string, VisibleQuestion>;
  resolutions: Map<string, boolean>;
};

type ActivityEvent = { sequence: number; kind: string; content: string };

function retainTool(
  tools: Map<string, ToolActivity>,
  tool: ToolActivity,
): void {
  tools.set(tool.id, tool);
  if (tools.size <= 64) return;

  for (const [id, previous] of tools) {
    if (previous.status !== "started") {
      tools.delete(id);
      return;
    }
  }

  const oldest = tools.keys().next();
  if (!oldest.done) tools.delete(oldest.value);
}

const pythonBufferLimits = { code: 16384, image: 174764, output: 131072 };

function appendPython(
  executions: Map<string, PythonExecution>,
  activity: PythonActivity,
): void {
  let execution = executions.get(activity.id);
  if (!execution) {
    if (executions.size >= 32) return;
    execution = {
      id: activity.id,
      code: "",
      output: "",
      image: "",
      status: "running",
    };
    executions.set(activity.id, execution);
  }

  if (execution.status === "failed") return;

  if (activity.channel === "status") {
    execution.status = activity.data;
    return;
  }

  const { channel, data } = activity;
  if (execution[channel].length + data.length > pythonBufferLimits[channel]) {
    execution.status = "failed";
    return;
  }

  execution[channel] += data;
}

function updatePlan(
  tasks: Map<string, VisibleTask>,
  activity: Extract<AgentActivity, { type: "plan" }>,
): void {
  const scope =
    activity.agent_id === null ? "orchestrator" : `agent:${activity.agent_id}`;
  const key = `${scope}:${activity.task.id}`;
  if (activity.operation === "delete") {
    tasks.delete(key);
    return;
  }

  if (tasks.has(key) || tasks.size < 64) {
    tasks.set(key, { ...activity.task, key, agentId: activity.agent_id });
  }
}

function showQuestion(
  state: Pick<ProjectionState, "questions" | "resolutions">,
  activity: Extract<AgentActivity, { type: "question" }>,
): void {
  if (!state.questions.has(activity.id) && state.questions.size >= 32) return;

  const cancelled = state.resolutions.get(activity.id);
  state.questions.set(activity.id, {
    id: activity.id,
    questions: activity.questions,
    resolved: cancelled !== undefined,
    cancelled: cancelled ?? false,
  });
}

function resolveQuestion(
  state: Pick<ProjectionState, "questions" | "resolutions">,
  activity: Extract<AgentActivity, { type: "question_resolved" }>,
): void {
  if (state.resolutions.has(activity.id) || state.resolutions.size < 32) {
    state.resolutions.set(activity.id, activity.cancelled);
  }

  const pending = state.questions.get(activity.id);
  if (pending) {
    pending.resolved = true;
    pending.cancelled = activity.cancelled;
  }
}

function applyActivity(state: ProjectionState, activity: AgentActivity): void {
  switch (activity.type) {
    case "usage":
      state.usage = activity;
      break;
    case "tool_status":
      retainTool(state.tools, activity);
      break;
    case "email_draft":
      if (state.emails.size < 8 && !state.emails.has(activity.id)) {
        state.emails.set(activity.id, activity);
      }
      break;
    case "python":
      appendPython(state.python, activity);
      break;
    case "billing":
      state.billing = activity;
      break;
    case "warning":
      state.warnings.add(activity.source);
      break;
    case "phase":
      state.phase = activity;
      break;
    case "plan":
      updatePlan(state.tasks, activity);
      break;
    case "question":
      showQuestion(state, activity);
      break;
    case "question_resolved":
      resolveQuestion(state, activity);
      break;
    case "web_research":
      // Research sites use their own distinct-search replay window.
      break;
  }
}

/** Replay the accepted activity stream into the visible Pengolo state. */
export function projectActivities(
  events: readonly ActivityEvent[],
): ActivityProjection {
  const state: ProjectionState = {
    usage: null,
    tools: new Map(),
    billing: null,
    python: new Map(),
    emails: new Map(),
    warnings: new Set(),
    phase: null,
    tasks: new Map(),
    questions: new Map(),
    resolutions: new Map(),
  };
  const ordered = events
    .filter((event) => event.kind === "activity")
    .sort((left, right) => left.sequence - right.sequence);
  const seen = new Set<number>();

  for (const event of ordered) {
    if (seen.has(event.sequence)) continue;
    seen.add(event.sequence);

    const activity = parseActivity(event.content);
    if (activity) applyActivity(state, activity);
  }

  return {
    usage: state.usage,
    tools: [...state.tools.values()],
    billing: state.billing,
    python: [...state.python.values()],
    emails: [...state.emails.values()],
    warnings: [...state.warnings],
    phase: state.phase,
    tasks: [...state.tasks.values()],
    questions: [...state.questions.values()],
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
