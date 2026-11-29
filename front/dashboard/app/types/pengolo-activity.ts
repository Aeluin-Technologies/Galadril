/** Contracts shared by the Pengolo activity decoder and its consumers. */

export type TaskStatus =
  "pending" | "in_progress" | "completed" | "cancelled" | "blocked";
export interface PlanTask {
  id: string;
  content: string;
  status: TaskStatus;
  active_form: string;
  parent_id: string | null;
}
export interface QuestionOption {
  label: string;
  description: string | null;
}
export interface AgentQuestion {
  header: string;
  question: string;
  options: QuestionOption[];
  multi_select: boolean;
}
export const warningSources = [
  "search",
  "graph",
  "causal",
  "library",
  "document_search",
  "search_evidence",
  "read_file",
  "attachment",
  "web",
  "run_python",
  "tool",
] as const;
export type WarningSource = (typeof warningSources)[number];

declare const mailboxAddress: unique symbol;

/** A single envelope recipient checked against the draft wire contract. */
export type MailboxAddress = string & { readonly [mailboxAddress]: true };

export type PythonStatus = "running" | "completed" | "failed";

export type PythonActivity = { type: "python"; id: string } & (
  | { channel: "status"; data: PythonStatus }
  | { channel: "code" | "output" | "image"; data: string }
);

export interface EmailProposal {
  type: "email_draft";
  id: string;
  to: MailboxAddress[];
  cc: MailboxAddress[];
  bcc: MailboxAddress[];
  subject: string;
  body: string;
  reply_source?: { account: string; message: string };
}
export interface WebSite {
  origin: string;
  result_count: number;
}
export interface WebResearchActivity {
  type: "web_research";
  id: string;
  sites: WebSite[];
}
export interface UsageActivity {
  type: "usage";
  requests: number;
  tool_calls: number;
  input_tokens: number;
  output_tokens: number;
  elapsed_seconds: number;
  cost_usd: number | null;
  stop_reason: "budget" | "timeout" | "error" | null;
}
export interface ToolActivity {
  type: "tool_status";
  id: string;
  name: string;
  status: "started" | "completed" | "failed";
}
export type AgentActivity =
  | UsageActivity
  | ToolActivity
  | WebResearchActivity
  | EmailProposal
  | {
      type: "billing";
      provider: "chatgpt" | "api";
      reason: "connected" | "not_connected" | "quota" | "model_unavailable";
    }
  | PythonActivity
  | { type: "warning"; source: WarningSource }
  | {
      type: "phase";
      phase: "thinking" | "writing" | "tool" | "agent" | "waiting";
      agent_id: string | null;
    }
  | {
      type: "plan";
      operation: "upsert" | "delete";
      agent_id: string | null;
      task: PlanTask;
    }
  | { type: "question"; id: string; questions: AgentQuestion[] }
  | { type: "question_resolved"; id: string; cancelled: boolean };
export interface VisibleTask extends PlanTask {
  key: string;
  agentId: string | null;
}
export interface VisibleQuestion {
  id: string;
  questions: AgentQuestion[];
  resolved: boolean;
  cancelled: boolean;
}
export interface ActivityProjection {
  usage: UsageActivity | null;
  tools: ToolActivity[];
  billing: Extract<AgentActivity, { type: "billing" }> | null;
  python: PythonExecution[];
  emails: EmailProposal[];
  warnings: WarningSource[];
  phase: Extract<AgentActivity, { type: "phase" }> | null;
  tasks: VisibleTask[];
  questions: VisibleQuestion[];
}

export interface PythonExecution {
  id: string;
  code: string;
  output: string;
  image: string;
  status: PythonStatus;
}
