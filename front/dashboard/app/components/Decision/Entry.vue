<script setup lang="ts">
import { studyReference, type Decision } from "~/utils/decision";
import type { Search } from "~/utils/optimization";
import type { PartitionReport } from "~/utils/partition";
import { records } from "../../../shared/records";
const props = defineProps<{
  report: PartitionReport;
  search: Search;
  decision: Decision | null;
  scopes: { value: string; label: string }[];
  pipeline: string;
  step: string;
  revision: string;
  group?: string;
  pattern?: string;
}>();
const emit = defineEmits<{ received: [result: PartitionReport]; denied: [] }>();
const { t } = useI18n();
const options = (values: string[]) =>
  values.map((value) => ({ value, label: t("decision." + value) }));
const population = ref("");
const indicator = ref(props.report.scenario?.plan.observe[0] ?? "");
const objective = ref("min");
const threshold = ref("");
const horizon = ref("86400000");
const grace = ref("0");
const cost = ref("0");
const design = ref("observational");
const randomized = ref(false);
const method = ref("paired_policy");
const version = ref("1");
const nodes = ref<string[]>([]);
const entity = ref(""),
  run = ref(""),
  graph = ref("");
const eligible = props.search.candidates.filter(
  (c) =>
    c.feasible && (!props.search.stochastic || c.id === props.search.selected),
);
const alternatives = eligible.map((c) => ({
  value: c.id,
  label:
    c.id +
    " · " +
    Object.entries(c.values)
      .map(([k, v]) => k + " = " + v)
      .join(", "),
}));
const candidate = ref("");
const reason = ref("");
const fraction = ref("");
const receipt = ref("");
const source = ref("single");
const unit = ref("");
const context = ref("");
const arm = ref("chosen");
const node = ref(props.decision?.protocol.nodes[0] ?? "");
const allowedScopes = computed(() =>
  props.scopes.filter((s) => props.decision?.protocol.nodes.includes(s.value)),
);
const at = ref("");
const outcome = ref("");
const missing = ref(false);
const propensity = ref("");
const batch = ref("");
const key = ref("");
const sha = ref("");
const confirm = ref(false);
const phase = props.decision?.phase;
const event = ref("observe");
const start = props.decision?.history.find(
  (h) => h.kind === (phase === "frozen" ? "freeze" : "execute"),
)?.at;
const check = (condition: boolean) => {
  if (!condition) throw new Error("INVALID_EVENT");
};
const quantity = (s: string) => {
  const n = Number(s);
  check(
    /^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/.test(s.trim()) &&
      Number.isFinite(n) &&
      Math.abs(n) <= Number.MAX_SAFE_INTEGER,
  );
  return n;
};
const label = (s: string, max: number) =>
  !!s.trim() && s.length <= max && !/\p{Cc}/u.test(s);
const named = (s: string) => /^[a-zA-Z][a-zA-Z0-9_]{0,62}$/.test(s);
const registration = () => {
  const horizon_ms = quantity(horizon.value),
    grace_ms = quantity(grace.value),
    cost_weight = quantity(cost.value);
  check(
    named(population.value) &&
      nodes.value.length > 0 &&
      nodes.value.length <= 8 &&
      !!indicator.value,
  );
  check(
    [horizon_ms, grace_ms].every(
      (n) => Number.isSafeInteger(n) && n >= 0 && n <= 31536000000,
    ) &&
      horizon_ms > 0 &&
      cost_weight >= 0,
  );
  check(named(method.value) && label(version.value, 64));
  check(design.value !== "randomized" || randomized.value);
  return {
    kind: "register",
    ...(entity.value || run.value || graph.value
      ? { study: studyReference(entity.value, run.value, graph.value) }
      : {}),
    protocol: {
      indicator: indicator.value,
      population: population.value,
      nodes: nodes.value,
      objective: objective.value,
      threshold: quantity(threshold.value),
      horizon_ms,
      grace_ms,
      design: design.value,
      assumptions:
        design.value === "randomized"
          ? [
              "random_assignment",
              "no_interference",
              "consistency",
              "positive_support",
            ]
          : [],
      cost_weight,
      method: method.value,
      method_version: version.value,
    },
  };
};
const rows = () => {
  if (source.value === "batch") {
    const data: unknown = JSON.parse(batch.value);
    return records(data);
  }
  return [
    {
      unit: unit.value,
      node: node.value,
      context: context.value,
      arm: arm.value,
      at_ms: /Z$/.test(at.value) ? Date.parse(at.value) : NaN,
      value: missing.value ? null : quantity(outcome.value),
      propensity: propensity.value ? quantity(propensity.value) : null,
    },
  ];
};
const observation = () => {
  if (source.value === "raw") {
    check(!!key.value.trim() && /^[a-f0-9]{64}$/.test(sha.value));
    return { kind: "observe", key: key.value.trim(), sha256: sha.value };
  }
  const memory = props.decision;
  if (!memory || !start) throw new Error("MISSING_EXECUTION");
  const items = rows();
  const ids = new Set(memory.samples.map((s) => s.unit));
  check(
    items.length > 0 &&
      items.length <= 64 &&
      items.length + memory.samples.length <= 128,
  );
  for (const row of items) {
    check(Object.keys(row).length === 7);
    const { unit, node, arm, context, at_ms, value, propensity } = row;
    if (
      typeof unit !== "string" ||
      ids.has(unit) ||
      !/^[a-zA-Z0-9_-]{1,64}$/.test(unit)
    )
      throw new Error("INVALID_UNIT");
    ids.add(unit);
    check(
      typeof node === "string" &&
        memory.protocol.nodes.includes(node) &&
        typeof context === "string" &&
        named(context),
    );
    check(arm === "chosen" || arm === "reference");
    check(
      typeof at_ms === "number" &&
        Number.isSafeInteger(at_ms) &&
        at_ms > start &&
        at_ms <= Date.now() &&
        at_ms <= start + memory.protocol.horizon + memory.protocol.grace,
    );
    check(
      value === null ||
        (typeof value === "number" &&
          Number.isFinite(value) &&
          Math.abs(value) <= Number.MAX_SAFE_INTEGER),
    );
    check(
      propensity === null ||
        (typeof propensity === "number" && propensity >= 0 && propensity <= 1),
    );
  }
  return { kind: "observe", rows: items };
};
const payload = () => {
  if (!phase) return registration();
  if (phase === "registered") {
    check(
      eligible.some((c) => c.id === candidate.value) &&
        label(reason.value, 256),
    );
    return {
      kind: "approve",
      candidate: candidate.value,
      reason: reason.value.trim(),
    };
  }
  if (phase === "approved") {
    const f = quantity(fraction.value);
    check(f > 0 && f <= 1 && label(receipt.value, 128));
    return { kind: "execute", fraction: f, receipt: receipt.value.trim() };
  }
  if (event.value === "freeze") {
    check(
      confirm.value &&
        phase === "learning" &&
        !!props.decision?.evaluation?.proposal,
    );
    return { kind: "freeze" };
  }
  return observation();
};
const command = computed(() => {
  try {
    return { version: 1, ...payload() };
  } catch {
    return null;
  }
});
</script>
<template>
  <PipelinePartitionRun
    :pipeline="pipeline"
    :step="step"
    :report="report"
    :revision="revision"
    :pattern="pattern"
    :group="group"
    :decision="command"
    replay-only
    @received="emit('received', $event)"
    @denied="emit('denied')"
  >
    <template v-if="!decision">
      <h4 class="ui-heading-section">{{ t("decision.register") }}</h4>
      <UiInput
        v-model="population"
        :label="t('decision.population')"
        :help="t('decision.names')"
      />
      <div class="grid gap-3 md:grid-cols-3">
        <UiSelect
          v-model="indicator"
          :label="t('decision.indicator')"
          :options="
            report.scenario?.plan.observe.map((value) => ({
              value,
              label: value,
            })) ?? []
          "
        />
        <UiSelect
          v-model="objective"
          :label="t('decision.objective')"
          :options="options(['min', 'max'])"
        />
        <UiInput v-model="threshold" :label="t('decision.threshold')" />
        <UiInput v-model="horizon" :label="t('decision.horizon')" />
        <UiInput v-model="grace" :label="t('decision.grace')" />
        <UiInput v-model="cost" :label="t('decision.weight')" />
      </div>
      <fieldset class="grid gap-2">
        <legend>{{ t("decision.nodes") }}</legend>
        <UiCheckbox
          v-for="s in props.scopes"
          :key="s.value"
          :model-value="nodes.includes(s.value)"
          :label="s.label"
          @update:model-value="
            (checked) =>
              (nodes = checked
                ? [...nodes, s.value]
                : nodes.filter((n) => n !== s.value))
          "
        />
      </fieldset>
      <UiSelect
        v-model="design"
        :label="t('decision.design')"
        :options="options(['observational', 'randomized'])"
      />
      <UiCheckbox
        v-if="design === 'randomized'"
        v-model="randomized"
        :label="t('decision.confirmRandom')"
      />
      <details>
        <summary class="cursor-pointer">{{ t("decision.study") }}</summary>
        <p>{{ t("decision.studyHelp") }}</p>
        <UiInput v-model="entity" :label="t('study.entity')" />
        <UiInput v-model="run" :label="t('study.pin')" />
        <UiInput v-model="graph" :label="t('decision.graph')" />
      </details>
      <details>
        <summary class="cursor-pointer">{{ t("decision.method") }}</summary>
        <UiInput v-model="method" :label="t('decision.method')" /><UiInput
          v-model="version"
          :label="t('decision.version')"
        />
      </details>
    </template>
    <template v-else-if="phase === 'registered'">
      <UiSelect
        v-model="candidate"
        :label="t('decision.approve')"
        :options="alternatives"
      />
      <UiTextarea v-model="reason" :label="t('decision.reason')" :rows="2" />
    </template>
    <template v-else-if="phase === 'approved'">
      <UiInput v-model="fraction" :label="t('decision.fraction')" />
      <UiInput v-model="receipt" :label="t('decision.receipt')" />
    </template>
    <template v-else>
      <UiSelect
        v-if="phase === 'learning' && decision.evaluation?.proposal"
        v-model="event"
        :label="t('decision.event')"
        :options="options(['observe', 'freeze'])"
      />
      <UiCheckbox
        v-if="event === 'freeze'"
        v-model="confirm"
        :label="t('decision.lock')"
      />
      <template v-else>
        <UiAlert v-if="phase === 'frozen'" tone="warning">{{
          t("decision.once")
        }}</UiAlert>
        <p v-if="start">
          {{
            t("decision.window", {
              start: new Date(start).toISOString(),
              end: new Date(start + decision.protocol.horizon).toISOString(),
              grace: new Date(
                start + decision.protocol.horizon + decision.protocol.grace,
              ).toISOString(),
            })
          }}
        </p>
        <UiSelect
          v-model="source"
          :label="t('decision.source')"
          :options="options(['single', 'batch', 'raw'])"
        />
        <template v-if="source === 'raw'">
          <UiInput v-model="key" :label="t('decision.key')" />
          <UiInput v-model="sha" :label="t('decision.hash')" />
        </template>
        <template v-else-if="source === 'batch'">
          <UiTextarea v-model="batch" :rows="5" :label="t('decision.batch')" />
        </template>
        <div v-else class="grid gap-3 md:grid-cols-2">
          <UiInput v-model="unit" :label="t('decision.unit')" />
          <UiInput
            v-model="context"
            :label="t('decision.context')"
            :help="t('decision.names')"
          />
          <UiSelect
            v-model="arm"
            :label="t('decision.arm')"
            :options="options(['chosen', 'reference'])"
          />
          <UiSelect
            v-model="node"
            :label="t('decision.scope')"
            :options="allowedScopes"
          />
          <UiInput
            v-model="at"
            :label="t('decision.at')"
            :help="t('decision.iso')"
          />
          <UiInput v-model="propensity" :label="t('decision.propensity')" />
          <UiCheckbox v-model="missing" :label="t('decision.missing')" />
          <UiInput
            v-if="!missing"
            v-model="outcome"
            :label="t('decision.value')"
          />
        </div>
        <details v-if="source !== 'single'">
          <summary class="cursor-pointer">{{ t("decision.format") }}</summary>
          <pre class="overflow-x-auto">{{
            JSON.stringify(
              [
                {
                  unit: "u1",
                  node,
                  context: "A",
                  arm: "chosen",
                  at_ms: (start ?? 0) + 1,
                  value: null,
                  propensity: null,
                },
              ],
              null,
              2,
            )
          }}</pre>
        </details>
      </template>
    </template>
    <p v-if="!command" role="status">{{ t("decision.invalid") }}</p>
  </PipelinePartitionRun>
</template>
