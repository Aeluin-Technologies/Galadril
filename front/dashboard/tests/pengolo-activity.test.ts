import { required } from "./support.ts";
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  projectActivities,
  webResearchSites,
} from "../app/utils/pengolo-activity.ts";
import { parseActivity } from "../app/utils/pengolo-activity-codec.ts";

test("billing transitions survive replay without exposing account credentials", () => {
  const billing = { type: "billing", provider: "api", reason: "quota" };
  assert.deepEqual(parseActivity(JSON.stringify(billing)), billing);
  assert.deepEqual(
    projectActivities([
      { sequence: 1, kind: "activity", content: JSON.stringify(billing) },
    ]).billing,
    billing,
  );
  assert.equal(
    parseActivity(JSON.stringify({ ...billing, token: "secret" })),
    null,
  );
  assert.equal(
    parseActivity(JSON.stringify({ ...billing, reason: "arbitrary" })),
    null,
  );
});

test("source warnings survive replay without accepting private error details", () => {
  const warning = { type: "warning", source: "read_file" };
  const events = [1, 2].map((sequence) => ({
    sequence,
    kind: "activity",
    content: JSON.stringify(warning),
  }));
  assert.deepEqual(projectActivities(events).warnings, ["read_file"]);
  assert.equal(
    parseActivity(JSON.stringify({ ...warning, details: "private" })),
    null,
  );
  assert.equal(
    parseActivity(JSON.stringify({ ...warning, source: "arbitrary" })),
    null,
  );
});

test("replayed plans keep the root task and a named agent task independent", () => {
  const plan = (
    sequence: number,
    agentId: string | null,
    operation: "upsert" | "delete",
  ) => ({
    sequence,
    kind: "activity",
    content: JSON.stringify({
      type: "plan",
      operation,
      agent_id: agentId,
      task: { id: "shared", content: "Inspect sources", status: "pending" },
    }),
  });
  const root = plan(1, null, "upsert");
  const agent = plan(2, "orchestrator", "upsert");
  const deleted = plan(3, "orchestrator", "delete");

  const tasks = projectActivities([agent, root, agent]).tasks;
  assert.deepEqual(
    tasks.map((task) => task.agentId),
    [null, "orchestrator"],
  );
  assert.equal(new Set(tasks.map((task) => task.key)).size, 2);
  assert.deepEqual(projectActivities([root, agent]).tasks, tasks);

  assert.deepEqual(projectActivities([deleted, agent, root, agent]).tasks, [
    required(tasks[0]),
  ]);
});

test("plans and human questions survive interleaved text, tools and duplicate replay", () => {
  const question = {
    type: "question",
    id: "q1",
    questions: [
      {
        header: "Sources",
        question: "Which sources?",
        options: [
          { label: "Official", description: null },
          { label: "All public", description: null },
        ],
        multi_select: false,
      },
    ],
  };
  const events = [
    { sequence: 1, kind: "content", content: "Initial explanation" },
    {
      sequence: 2,
      kind: "activity",
      content: JSON.stringify({
        type: "plan",
        operation: "upsert",
        agent_id: null,
        task: {
          id: "research",
          content: "Check sources",
          status: "in_progress",
          active_form: "Checking sources",
          parent_id: null,
        },
      }),
    },
    { sequence: 3, kind: "activity", content: JSON.stringify(question) },
    { sequence: 4, kind: "tool", content: "search" },
    {
      sequence: 5,
      kind: "activity",
      content: JSON.stringify({
        type: "question_resolved",
        id: "q1",
        cancelled: false,
      }),
    },
    {
      sequence: 6,
      kind: "activity",
      content: JSON.stringify({
        type: "plan",
        operation: "upsert",
        agent_id: null,
        task: {
          id: "research",
          content: "Check sources",
          status: "completed",
          active_form: "",
          parent_id: null,
        },
      }),
    },
  ];
  const state = projectActivities([...events, ...events]);
  assert.equal(state.tasks.length, 1);
  assert.equal(required(state.tasks[0]).status, "completed");
  assert.equal(state.questions.length, 1);
  assert.equal(required(state.questions[0]).resolved, true);
  assert.equal(required(state.questions[0]).cancelled, false);
});

test("hidden reasoning, invalid questions and unknown fields never become display activity", () => {
  for (const payload of [
    { type: "phase", phase: "thinking", content: "private reasoning" },
    { type: "question", id: "q1", questions: [] },
    { type: "question_resolved", id: "q1", cancelled: "no" },
    { type: "phase", phase: "unknown" },
  ])
    assert.equal(parseActivity(JSON.stringify(payload)), null);
  assert.equal(parseActivity("not json"), null);
  assert.equal(parseActivity("x".repeat(65537)), null);
});
test("Python execution replays bounded code, stdout and image fragments in order", () => {
  const event = (sequence: number, channel: string, data: string) => ({
    sequence,
    kind: "activity",
    content: JSON.stringify({ type: "python", id: "run1", channel, data }),
  });
  const state = projectActivities([
    event(3, "output", "42"),
    event(1, "code", "print("),
    event(2, "code", "42)"),
    event(4, "status", "completed"),
  ]);
  assert.equal(state.python[0]?.code, "print(42)");
  assert.equal(state.python[0]?.output, "42");
  assert.equal(state.python[0]?.status, "completed");
  assert.equal(
    parseActivity(
      JSON.stringify({
        type: "python",
        id: "run1",
        channel: "image",
        data: "<script>",
      }),
    ),
    null,
  );
  assert.equal(
    parseActivity(
      JSON.stringify({
        type: "python",
        id: "run1",
        channel: "code",
        data: "x".repeat(257),
      }),
    ),
    null,
  );
});

test("email proposals survive replay without sender authority", () => {
  const draft = {
    type: "email_draft",
    id: "draft_1",
    to: ["to@example.org"],
    cc: [],
    bcc: ["private@example.org"],
    subject: "Hello",
    body: "A draft",
  };
  assert.deepEqual(parseActivity(JSON.stringify(draft)), draft);
  assert.equal(
    parseActivity(JSON.stringify({ ...draft, account: "chosen-by-model" })),
    null,
  );
  assert.deepEqual(
    projectActivities(
      [1, 2].map((sequence) => ({
        sequence,
        kind: "activity",
        content: JSON.stringify(draft),
      })),
    ).emails,
    [draft],
  );
});

test("email proposals reject malformed addresses in every recipient field", () => {
  const draft = {
    type: "email_draft",
    id: "draft_1",
    to: ["user+draft@example.org"],
    cc: [],
    bcc: [],
    subject: "Hello",
    body: "A draft",
  };

  assert.deepEqual(parseActivity(JSON.stringify(draft)), draft);
  for (const field of ["to", "cc", "bcc"]) {
    for (const address of ["@", "two@@example.org", "user@", "@example.org"]) {
      assert.equal(
        parseActivity(JSON.stringify({ ...draft, [field]: [address] })),
        null,
        `${field} accepted ${address}`,
      );
    }
  }
});

test("bounded decoder rejects usage coercion and normalizes an absent phase agent", () => {
  const usage = {
    type: "usage",
    requests: 0,
    tool_calls: 0,
    input_tokens: 1,
    output_tokens: 2,
    elapsed_seconds: 0.5,
    cost_usd: null,
    stop_reason: "budget",
  };

  assert.deepEqual(parseActivity(JSON.stringify(usage)), usage);
  for (const invalid of [
    { requests: -1 },
    { requests: Number.MAX_SAFE_INTEGER + 1 },
    { elapsed_seconds: "0.5" },
    { cost_usd: -0.5 },
    { stop_reason: "finished" },
  ]) {
    assert.equal(parseActivity(JSON.stringify({ ...usage, ...invalid })), null);
  }
  assert.deepEqual(
    parseActivity(JSON.stringify({ type: "phase", phase: "waiting" })),
    { type: "phase", phase: "waiting", agent_id: null },
  );
});

test("research events enforce distinct origins and the aggregate result budget", () => {
  const event = {
    type: "web_research",
    id: "research",
    sites: [
      { origin: "https://example.com", result_count: 4 },
      { origin: "https://example.org", result_count: 4 },
    ],
  };
  assert.deepEqual(parseActivity(JSON.stringify(event)), event);

  const overBudget = {
    ...event,
    sites: [...event.sites, { origin: "https://example.net", result_count: 1 }],
  };
  const duplicate = {
    ...event,
    sites: [
      { origin: "https://example.com", result_count: 4 },
      { origin: "https://example.com", result_count: 3 },
    ],
  };
  assert.equal(parseActivity(JSON.stringify(overBudget)), null);
  assert.equal(parseActivity(JSON.stringify(duplicate)), null);
});

test("reply proposals preserve an opaque source binding without trusting reply headers", () => {
  const draft = {
    type: "email_draft",
    id: "reply_1",
    to: ["to@example.org"],
    cc: [],
    bcc: [],
    subject: "Re: Question",
    body: "Reply",
    reply_source: { account: "a".repeat(32), message: "b".repeat(32) },
  };
  assert.deepEqual(parseActivity(JSON.stringify(draft)), draft);
  assert.equal(
    parseActivity(
      JSON.stringify({
        ...draft,
        reply_source: { ...draft.reply_source, tenant: "other" },
      }),
    ),
    null,
  );
  assert.equal(
    parseActivity(
      JSON.stringify({
        ...draft,
        reply_source: { account: "forged", message: "b".repeat(32) },
      }),
    ),
    null,
  );
});

test("search source summaries deduplicate replay and exclude private origins", () => {
  const activity = {
    type: "web_research",
    id: "one",
    sites: [{ origin: "https://example.com", result_count: 2 }],
  };
  assert.deepEqual(parseActivity(JSON.stringify(activity)), activity);
  const event = {
    sequence: 1,
    kind: "activity",
    content: JSON.stringify(activity),
  };
  assert.deepEqual(webResearchSites([event, event]), activity.sites);
  for (const origin of [
    "http://127.0.0.1",
    "https://localhost",
    "https://example.com/private?secret=1",
    "javascript:alert(1)",
  ])
    assert.equal(
      parseActivity(
        JSON.stringify({ ...activity, sites: [{ origin, result_count: 1 }] }),
      ),
      null,
    );
});

test("execution events preserve public tool outcomes and usage without accepting internal reasoning", () => {
  const usage = {
    type: "usage",
    requests: 4,
    tool_calls: 12,
    input_tokens: 500,
    output_tokens: 120,
    elapsed_seconds: 42,
    cost_usd: null,
    stop_reason: null,
  };
  const tool = {
    type: "tool_status",
    id: "call_1",
    name: "web_search",
    status: "completed",
  };
  assert.deepEqual(parseActivity(JSON.stringify(usage)), usage);
  assert.deepEqual(parseActivity(JSON.stringify(tool)), tool);
  assert.equal(
    parseActivity(JSON.stringify({ ...usage, reasoning: "hidden" })),
    null,
  );
  const projected = projectActivities(
    [usage, tool].map((event, index) => ({
      sequence: index + 1,
      kind: "activity",
      content: JSON.stringify(event),
    })),
  );
  assert.deepEqual(projected.usage, usage);
  assert.deepEqual(projected.tools, [tool]);
});

test("long investigations keep a bounded window of visible tool activity", () => {
  const events = Array.from({ length: 100 }, (_, index) => ({
    sequence: index + 1,
    kind: "activity",
    content: JSON.stringify({
      type: "tool_status",
      id: `call_${index}`,
      name: "web_search",
      status: "completed",
    }),
  }));
  const activity = projectActivities(events);
  assert.equal(activity.tools.length, 64);
  assert.equal(activity.tools.at(-1)?.id, "call_99");
});

test("a late success cannot clear a Python stream that exceeded its limit", () => {
  const fragments = Array.from({ length: 65 }, () => ({
    channel: "code",
    data: "x".repeat(256),
  }));
  const events = [...fragments, { channel: "status", data: "completed" }].map(
    (event, index) => ({
      sequence: index + 1,
      kind: "activity",
      content: JSON.stringify({ type: "python", id: "code-1", ...event }),
    }),
  );

  const execution = required(projectActivities(events).python[0]);
  assert.equal(execution.code.length, 16384);
  assert.equal(execution.status, "failed");
});

test("Python activity accepts only bounded fragments and known terminal states", () => {
  const activity = { type: "python", id: "calculation" };
  for (const fragment of [
    { channel: "code", data: "" },
    { channel: "output", data: "λ".repeat(256) },
    { channel: "image", data: "A".repeat(2048) },
    { channel: "status", data: "failed" },
  ]) {
    const event = { ...activity, ...fragment };
    assert.deepEqual(parseActivity(JSON.stringify(event)), event);
  }

  for (const fragment of [
    { channel: "code", data: "λ".repeat(257) },
    { channel: "stderr", data: "private" },
    { channel: "image", data: "A".repeat(2049) },
    { channel: "image", data: "data:image/png" },
    { channel: "status", data: "unknown" },
    { channel: "status", data: true },
    { channel: "output", data: "text", id: "" },
  ]) {
    assert.equal(
      parseActivity(JSON.stringify({ ...activity, ...fragment })),
      null,
    );
  }
});

test("envelope size is bounded in UTF-8 bytes", () => {
  const draft = {
    type: "email_draft",
    id: "draft-utf8",
    to: ["recipient@example.org"],
    cc: [],
    bcc: [],
    subject: "Hello",
  };
  const smaller = { ...draft, body: "😀".repeat(16000) };
  const larger = { ...draft, body: "😀".repeat(16384) };

  assert.deepEqual(parseActivity(JSON.stringify(smaller)), smaller);
  assert.equal(parseActivity(JSON.stringify(larger)), null);
  assert.equal(parseActivity("null"), null);
  assert.equal(parseActivity("[]"), null);
});
