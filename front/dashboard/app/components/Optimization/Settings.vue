<script setup lang="ts">
import {
  problemDraft,
  type ProblemDraft,
  type MeasureDraft,
} from "~/utils/optimization";
import type { ScenarioPlan } from "~/utils/scenario";
import { parseObject } from "../../../shared/records";
const props = defineProps<{ plan: ScenarioPlan }>();
const draft = defineModel<ProblemDraft | null>({ required: true });
const { t } = useI18n();
const control = computed(() =>
  props.plan.variables.flatMap((v) =>
    v.bounds
      ? [
          {
            value: v.name,
            label: v.name + " · " + v.bounds.min + " – " + v.bounds.max,
            min: v.bounds.min,
            max: v.bounds.max,
          },
        ]
      : [],
  ),
);
const measure = (): MeasureDraft => ({
  metric: props.plan.observe[0] ?? "",
  node: "",
  level: "",
  tick: "",
  aggregate: "mean",
  statistic: "mean",
  op: "ge",
  threshold: "0",
});
const objective = (i: number) => ({
  name: "goal" + i,
  weight: "1",
  target: "",
  direction: "min",
  measure: measure(),
});
const decision = (previous: ProblemDraft["decisions"]) => {
  const v =
    control.value.find(
      (option) => !previous.some((d) => d.variable === option.value),
    ) ?? control.value[0];
  if (!v) return;
  return {
    name: "control" + (previous.length + 1),
    variable: v.value,
    values: [...new Set([v.min, v.max])].join(", "),
    costs: "",
    at: "1",
    until: String(props.plan.horizon),
    node: "",
    condition: "",
    op: "ge",
    threshold: "0",
  };
};
const start = () => {
  const first = decision([]);
  if (!first) return;
  draft.value = {
    solver: "enumerate",
    solver_version: "1",
    evaluations: "16",
    batch: "4",
    validation: String(Math.max(32, props.plan.replications)),
    cost_limit: "",
    decisions: [first],
    objectives: [objective(1)],
    constraints: [],
  };
};
const addDecision = () => {
  if (!draft.value) return;
  const d = decision(draft.value.decisions);
  if (d) draft.value.decisions.push(d);
};
const source = ref("");
const invalid = ref(false);
const load = () => {
  try {
    draft.value = problemDraft(parseObject(source.value), props.plan);
    source.value = "";
    invalid.value = false;
  } catch {
    invalid.value = true;
  }
};
const settings: (
  | "solver"
  | "solver_version"
  | "evaluations"
  | "batch"
  | "validation"
  | "cost_limit"
)[] = [
  "solver",
  "solver_version",
  "evaluations",
  "batch",
  "validation",
  "cost_limit",
];
const tests = computed(() =>
  ["le", "ge"].map((value) => ({ value, label: t("scenario." + value) })),
);
</script>
<template>
  <section class="grid min-w-0 gap-3 border-t border-layer-border pt-3">
    <h4 class="ui-heading-section">{{ t("optimization.title") }}</h4>
    <p class="text-sm">{{ t("optimization.author") }}</p>
    <template v-if="!draft">
      <UiButton
        :disabled="!control.length"
        variant="secondary"
        @click="start"
        >{{ t("optimization.start") }}</UiButton
      >
      <details>
        <summary class="cursor-pointer">{{ t("optimization.import") }}</summary>
        <UiTextarea
          v-model="source"
          :label="t('optimization.source')"
          rows="6"
        />
        <UiAlert v-if="invalid" tone="danger">{{
          t("optimization.invalid")
        }}</UiAlert>
        <UiButton variant="secondary" @click="load">{{
          t("optimization.load")
        }}</UiButton>
      </details>
    </template>
    <template v-else>
      <p class="text-ui-meta">{{ t("optimization.solvers") }}</p>
      <div class="grid min-w-0 gap-2 sm:grid-cols-2">
        <UiInput
          v-for="k in settings"
          :key="k"
          v-model="draft[k]"
          :label="t('optimization.' + k)"
        />
      </div>
      <fieldset
        v-for="(d, i) in draft.decisions"
        :key="i"
        class="grid min-w-0 gap-2 bg-layer p-3"
      >
        <legend>{{ t("optimization.decision", { n: i + 1 }) }}</legend>
        <UiInput v-model="d.name" :label="t('optimization.name')" />
        <UiSelect
          v-model="d.variable"
          :label="t('scenario.variable')"
          :options="control"
        />
        <UiInput v-model="d.values" :label="t('optimization.values')" />
        <UiInput v-model="d.costs" :label="t('optimization.costs')" />
        <details>
          <summary class="cursor-pointer">
            {{ t("optimization.policy") }}
          </summary>
          <div class="grid gap-2">
            <UiInput v-model="d.at" :label="t('scenario.at')" />
            <UiInput v-model="d.until" :label="t('scenario.until')" />
            <UiInput v-model="d.node" :label="t('optimization.node')" />
            <UiSelect
              v-model="d.condition"
              :label="t('scenario.condition')"
              :options="[
                { value: '', label: t('scenario.always') },
                ...plan.variables.map((v) => ({
                  label: v.name,
                  value: v.name,
                })),
              ]"
            />
            <template v-if="d.condition">
              <UiSelect
                v-model="d.op"
                :options="tests"
                :label="t('scenario.op')"
              />
              <UiInput v-model="d.threshold" :label="t('scenario.threshold')" />
            </template>
          </div>
        </details>
        <UiButton
          variant="ghost"
          :disabled="draft.decisions.length === 1"
          @click="draft.decisions.splice(i, 1)"
          >{{ t("optimization.removeDecision") }}</UiButton
        >
      </fieldset>
      <UiButton
        variant="secondary"
        :disabled="draft.decisions.length >= 8"
        @click="addDecision"
        >{{ t("optimization.addDecision") }}</UiButton
      >
      <fieldset
        v-for="(o, i) in draft.objectives"
        :key="i"
        class="grid min-w-0 gap-2 bg-layer p-3"
      >
        <legend>{{ t("optimization.goal", { n: i + 1 }) }}</legend>
        <UiInput v-model="o.name" :label="t('optimization.name')" />
        <OptimizationMeasure v-model="o.measure" :plan="plan" />
        <UiSelect
          v-model="o.direction"
          :label="t('optimization.direction')"
          :options="
            ['min', 'max'].map((value) => ({
              value,
              label: t('optimization.' + value),
            }))
          "
        />
        <UiInput v-model="o.weight" :label="t('optimization.weight')" />
        <UiInput v-model="o.target" :label="t('optimization.target')" />
        <UiButton
          variant="ghost"
          :disabled="draft.objectives.length === 1"
          @click="draft.objectives.splice(i, 1)"
          >{{ t("optimization.removeObjective") }}</UiButton
        >
      </fieldset>
      <UiButton
        variant="secondary"
        :disabled="draft.objectives.length >= 4"
        @click="draft.objectives.push(objective(draft.objectives.length + 1))"
        >{{ t("optimization.addObjective") }}</UiButton
      >
      <fieldset
        v-for="(c, i) in draft.constraints"
        :key="i"
        class="grid min-w-0 gap-2 bg-layer p-3"
      >
        <legend>{{ t("optimization.constraint", { n: i + 1 }) }}</legend>
        <UiInput v-model="c.name" :label="t('optimization.name')" />
        <OptimizationMeasure v-model="c.measure" :plan="plan" />
        <UiSelect v-model="c.op" :options="tests" :label="t('scenario.op')" />
        <UiInput v-model="c.threshold" :label="t('optimization.limit')" />
        <UiButton variant="ghost" @click="draft.constraints.splice(i, 1)">{{
          t("optimization.removeConstraint")
        }}</UiButton>
      </fieldset>
      <UiButton
        variant="secondary"
        :disabled="draft.constraints.length >= 8"
        @click="
          draft.constraints.push({
            name: 'limit' + (draft.constraints.length + 1),
            op: 'le',
            threshold: '0',
            measure: measure(),
          })
        "
        >{{ t("optimization.addConstraint") }}</UiButton
      >
      <UiButton variant="ghost" @click="draft = null">{{
        t("optimization.disable")
      }}</UiButton>
    </template>
  </section>
</template>
